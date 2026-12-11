"""Unit tests for Hotfix V7b Slice S2 (builder/debugger 32768 ceilings and model maxTokens clamp)."""

import unittest

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.llm_factory import resolve_model_spec


class TestV7bSlice2Ceilings(unittest.TestCase):
    """Verify V7b builder/debugger output ceilings and model-declared maxTokens clamping."""

    def test_default_role_ceilings(self):
        """Builder and debugger default role ceilings are 32768 while ceiling_retry stays 10240."""
        self.assertEqual(DEFAULT_CONFIG["role_max_output_tokens"]["builder"], 32768)
        self.assertEqual(DEFAULT_CONFIG["role_max_output_tokens"]["debugger"], 32768)
        self.assertEqual(DEFAULT_CONFIG["ceiling_retry_max_tokens"], 10240)

    def test_resolve_model_spec_clamps_role_cap_to_declared_max_tokens(self):
        """resolve_model_spec returns 32768 when undeclared and clamps to 8192 when declared 8192."""
        cfg = load_config(overrides={"bare": True})
        spec_undeclared = resolve_model_spec(
            cfg,
            role="builder",
            provider="openrouter",
            model="undeclared/test-model",
        )
        self.assertEqual(spec_undeclared["max_tokens"], 32768)

        spec_declared = resolve_model_spec(
            cfg,
            role="builder",
            provider="openrouter",
            model="qwen/qwen3.8-27b",
        )
        self.assertEqual(spec_declared["max_tokens"], 8192)


if __name__ == "__main__":
    unittest.main()
