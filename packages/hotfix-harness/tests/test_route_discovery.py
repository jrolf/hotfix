"""Discovery of connections a machine can already use, fully offline.

Every case uses a temporary Hotfix home and a temporary working directory.
``os.getcwd`` is patched so a stray workspace ``.env`` is never read. Local
rows are handed in, or the local probe is patched, so no host port is touched.
Key values in these tests are obvious fakes and must never appear in a result.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_OPENROUTER_MODEL
from hotfix_harness.llm_factory import load_models_catalog
from hotfix_harness.onboarding import discover_ready_routes
from hotfix_harness.sovereignty.secrets import set_secret


class RouteDiscoveryTests(unittest.TestCase):
    """``discover_ready_routes`` reports names and sources, never key values."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        self.addCleanup(self._cwd.cleanup)
        # Workspace .env is read from the process cwd, not from the cwd argument.
        getcwd_patch = mock.patch("os.getcwd", return_value=self._cwd.name)
        getcwd_patch.start()
        self.addCleanup(getcwd_patch.stop)

    def _discover(self, env, local_options=None, **kwargs):
        """Call discovery against the temporary home, with local rows handed in."""
        if local_options is None and "local_options" not in kwargs:
            local_options = []
        return discover_ready_routes(
            home_dir=self._home.name,
            cwd=self._cwd.name,
            env=env,
            local_options=local_options,
            **kwargs
        )

    def test_nothing_on_the_machine_finds_nothing(self):
        """An empty environment and no live local server produce no rows."""
        self.assertEqual(self._discover({}), [])

    def test_environment_key_is_reported_by_name_and_source_never_by_value(self):
        """An Anthropic key in the environment is one cloud row, and the value stays out."""
        fake_key = "sk-ant-test-not-a-real-key"
        rows = self._discover({"ANTHROPIC_API_KEY": fake_key})
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["kind"], "cloud")
        self.assertEqual(row["provider"], "anthropic")
        self.assertEqual(row["secret_slot"], "ANTHROPIC_API_KEY")
        self.assertEqual(row["source"], "environment")
        catalog = load_models_catalog(home_dir=self._home.name, cwd=self._cwd.name)
        first_model = catalog["anthropic"]["models"][0]["id"]
        self.assertEqual(row["model"], first_model)
        self.assertNotIn(fake_key, json.dumps(rows))

    def test_saved_key_wins_and_the_gemini_alias_counts(self):
        """secrets.json outranks the environment, and GOOGLE_API_KEY answers for Gemini."""
        set_secret("OPENAI_API_KEY", "sk-test-saved", home_dir=self._home.name)
        rows = self._discover({
            "OPENAI_API_KEY": "sk-test-env",
            "GOOGLE_API_KEY": "g-test",
        })
        by_provider = {}
        for row in rows:
            by_provider[row["provider"]] = row
        self.assertEqual(by_provider["openai"]["source"], "secrets.json")
        self.assertIn("GOOGLE_API_KEY", by_provider["google"]["source"])
        dumped = json.dumps(rows)
        self.assertNotIn("sk-test-saved", dumped)
        self.assertNotIn("sk-test-env", dumped)
        self.assertNotIn("g-test", dumped)

    def test_cloud_rows_keep_catalog_order_and_openrouter_starts_on_the_recommended_model(self):
        """Found cloud keys follow catalog order, and OpenRouter starts on the recommended model."""
        rows = self._discover({
            "DEEPSEEK_API_KEY": "sk-deepseek-test",
            "OPENROUTER_API_KEY": "sk-or-v1-test-not-a-real-key",
            "ANTHROPIC_API_KEY": "sk-ant-test-not-a-real-key",
        })
        self.assertEqual([row["provider"] for row in rows], ["openrouter", "anthropic", "deepseek"])
        self.assertEqual(rows[0]["model"], DEFAULT_OPENROUTER_MODEL)

    def test_the_keychain_is_never_asked(self):
        """Discovery must not query the Keychain, even when nothing else has a key."""
        keychain = mock.Mock(return_value="")
        with mock.patch("hotfix_harness.sovereignty.secrets._keychain_get", keychain):
            self._discover({})
        keychain.assert_not_called()

    def test_only_ready_local_servers_are_listed_after_cloud_keys(self):
        """A ready local server is listed after cloud keys. Unready and auth-gated servers are not."""
        local_options = [
            {
                "provider": "ollama",
                "name": "Ollama",
                "base_url": "http://localhost:11434/v1",
                "default_model": "qwen2.5-coder",
                "secret_slot": "",
                "key_source": "",
                "ready": True,
                "reachable": True,
                "auth_required": False,
            },
            {
                "provider": "vllm",
                "name": "vLLM",
                "base_url": "http://localhost:8000/v1",
                "default_model": "qwen4",
                "secret_slot": "",
                "key_source": "",
                "ready": False,
                "reachable": True,
                "auth_required": False,
            },
            {
                "provider": "ai-server-01",
                "name": "AI-SERVER-01",
                "base_url": "http://localhost:8741/v1",
                "default_model": "default",
                "secret_slot": "AI_SERVER_API_KEY",
                "key_source": "",
                "ready": False,
                "reachable": True,
                "auth_required": True,
            },
        ]
        rows = self._discover({"GROQ_API_KEY": "gsk-test"}, local_options=local_options)
        self.assertEqual(rows[0]["provider"], "groq")
        self.assertEqual(rows[0]["kind"], "cloud")
        local_rows = [row for row in rows if row["kind"] == "local"]
        self.assertEqual(len(local_rows), 1)
        self.assertEqual(local_rows[0]["provider"], "ollama")
        self.assertTrue(local_rows[0]["detail"].startswith("running at"))
        self.assertEqual(rows[-1]["kind"], "local")

    def test_probing_is_delegated_and_can_be_turned_off(self):
        """Without handed-in rows, discovery asks the local probe, and probe_local=False turns it off."""
        probe = mock.Mock(return_value=[])
        with mock.patch("hotfix_harness.onboarding.list_local_provider_options", probe):
            discover_ready_routes(
                home_dir=self._home.name,
                cwd=self._cwd.name,
                env={},
            )
            discover_ready_routes(
                home_dir=self._home.name,
                cwd=self._cwd.name,
                env={},
                probe_local=False,
            )
        self.assertEqual(probe.call_args_list[0].kwargs["probe"], True)
        self.assertEqual(probe.call_args_list[1].kwargs["probe"], False)


if __name__ == "__main__":
    unittest.main()
