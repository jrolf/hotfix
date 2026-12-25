"""Default open local backends, Qwen presets in catalog, and strict AI-SERVER policy."""

import json
import os
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, STRICT_AI_SERVER_POLICY, assert_policy_safe_provider, merge_config
from hotfix_harness.llm_factory import load_models_catalog


class PolicyAndCatalogTests(unittest.TestCase):
    def test_default_policy_allows_common_local_backends(self):
        assert_policy_safe_provider("ollama", base_url="http://localhost:11434/v1", config=DEFAULT_CONFIG)
        assert_policy_safe_provider("vllm", base_url="http://localhost:8000/v1", config=DEFAULT_CONFIG)
        assert_policy_safe_provider("sglang", base_url="http://localhost:30000/v1", config=DEFAULT_CONFIG)
        assert_policy_safe_provider("llamacpp", base_url="http://localhost:8080/v1", config=DEFAULT_CONFIG)
        assert_policy_safe_provider("mlx-local", base_url="http://localhost:8741/v1", config=DEFAULT_CONFIG)

    def test_strict_policy_blocks_ollama_and_non_8741_ports(self):
        strict = merge_config(DEFAULT_CONFIG, STRICT_AI_SERVER_POLICY)
        with self.assertRaises(ValueError):
            assert_policy_safe_provider("ollama", base_url="http://localhost:11434/v1", config=strict)
        with self.assertRaises(ValueError):
            assert_policy_safe_provider("ai-server-01", base_url="http://localhost:8000/v1", config=strict)
        assert_policy_safe_provider("ai-server-01", base_url="http://localhost:8741/v1", config=strict)

    def test_packaged_catalog_has_qwen_local_presets(self):
        catalog = load_models_catalog()
        mlx = catalog.get("mlx-local") or catalog.get("ai-server-01") or {}
        compat = mlx.get("compat") or {}
        self.assertEqual(compat.get("thinkingFormat"), "qwen-chat-template")
        blob = json.dumps(catalog).lower()
        self.assertIn("qwen", blob)
        data_path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "src",
            "hotfix_harness",
            "data",
            "models.json",
        )
        with open(os.path.abspath(data_path), "r", encoding="utf-8") as handle:
            blob = handle.read().lower()
        self.assertNotIn("tailscale-host.example", blob)