"""Route checks that decide whether a frozen harness may start.

Each case builds a fake target folder that holds only a packaged catalog, then
calls ``prepare_generation_route``. No child process, no network, and no model.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from hotfix_harness.generations import prepare_generation_route
from hotfix_harness.sovereignty.secrets import set_secret


class GenerationRouteTests(unittest.TestCase):
    """``prepare_generation_route`` accepts a reachable provider and refuses the rest."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        self._target = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {
            "HOTFIX_HOME": self._home.name,
            "OPENROUTER_API_KEY": "",
            "CEREBRAS_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            "MLX_API_KEY": "",
        })
        self._env.start()
        self._write_target({
            "openrouter": {
                "name": "OpenRouter",
                "baseUrl": "https://openrouter.ai/api/v1",
                "api": "openai-completions",
                "apiKey": "$OPENROUTER_API_KEY",
                "models": [{"id": "x"}],
            }
        })

    def tearDown(self):
        self._env.stop()
        self._home.cleanup()
        self._cwd.cleanup()
        self._target.cleanup()

    def _write_target(self, providers):
        data_dir = os.path.join(self._target.name, "hotfix_harness", "data")
        os.makedirs(data_dir, exist_ok=True)
        path = os.path.join(data_dir, "models.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"providers": providers}, handle)

    def _write_home(self, providers):
        path = os.path.join(self._home.name, "models.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"providers": providers}, handle)

    def _build(self):
        return {"id": "hfx-test", "label": "HFX-TEST", "pythonpath": self._target.name}

    def _route(self, provider, model="x"):
        config = {"default_provider": provider, "default_model": model}
        return prepare_generation_route(
            self._build(),
            config,
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )

    def test_a_provider_the_target_already_knows_passes(self):
        set_secret("OPENROUTER_API_KEY", "fake-openrouter", home_dir=self._home.name)
        self.assertEqual(self._route("openrouter"), "")

    def test_a_live_only_provider_passes_after_the_home_catalog_is_completed(self):
        """Cerebras is in the installed catalog and not in this fake target."""
        self._write_home({"cerebras": {"models": [{"id": "qwen-3.8-27b"}]}})
        set_secret("CEREBRAS_API_KEY", "fake-cerebras", home_dir=self._home.name)
        self.assertEqual(self._route("cerebras", "qwen-3.8-27b"), "")
        with open(os.path.join(self._home.name, "models.json"), encoding="utf-8") as handle:
            entry = json.load(handle)["providers"]["cerebras"]
        self.assertEqual(entry["baseUrl"], "https://api.cerebras.ai/v1")

    def test_a_provider_with_no_endpoint_is_refused(self):
        problem = self._route("no-such-cloud")
        self.assertIn("no endpoint", problem)
        self.assertIn("no-such-cloud", problem)

    def test_a_native_protocol_the_target_lacks_is_refused(self):
        self._write_home({"anthropic": {"models": [{"id": "claude-sonnet-5-5"}]}})
        set_secret("ANTHROPIC_API_KEY", "fake-anthropic", home_dir=self._home.name)
        problem = self._route("anthropic", "claude-sonnet-5-5")
        self.assertIn("predates", problem)
        self.assertIn("Anthropic", problem)

    def test_a_missing_cloud_key_does_not_block_the_switch(self):
        """The readiness check reports a missing key after the harness starts."""
        self.assertEqual(self._route("openrouter"), "")

    def test_a_keyless_local_provider_passes(self):
        self._write_target({
            "vllm": {
                "name": "vLLM",
                "baseUrl": "http://localhost:8000/v1",
                "api": "openai-completions",
                "apiKey": "local",
                "models": [{"id": "local-model"}],
            }
        })
        self.assertEqual(self._route("vllm", "local-model"), "")
