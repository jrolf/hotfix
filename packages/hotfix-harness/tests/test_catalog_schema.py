"""Packaged catalog schema: shortName on every provider, thinkingLevels on every model."""

import json
import os
import unittest

from hotfix_harness.config import packaged_data_dir
from hotfix_harness.llm_factory import default_call_params
from hotfix_harness.sovereignty.credentials import KNOWN_CREDENTIAL_SLOTS


def _packaged_catalog():
    """Return the providers dict from the packaged ``models.json``, ignoring home overrides."""
    path = os.path.join(packaged_data_dir(), "models.json")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)["providers"]


class CatalogSchemaTests(unittest.TestCase):
    """The 0.16 catalog names every provider briefly and lists each model's thinking levels."""

    def test_every_provider_has_short_name_and_every_model_has_thinking_levels(self):
        catalog = _packaged_catalog()
        self.assertIn("cerebras", catalog)
        self.assertIn("groq", catalog)
        for provider_id, entry in catalog.items():
            self.assertTrue(str(entry.get("shortName") or "").strip(), provider_id)
            models = entry.get("models") or []
            self.assertTrue(models, provider_id)
            for model in models:
                self.assertIn("thinkingLevels", model, "%s/%s" % (provider_id, model.get("id")))
                self.assertIsInstance(model["thinkingLevels"], list)

    def test_cerebras_and_groq_rows_match_the_batch_spec(self):
        catalog = _packaged_catalog()
        cerebras = catalog["cerebras"]
        groq = catalog["groq"]
        self.assertEqual(cerebras["baseUrl"], "https://api.cerebras.ai/v1")
        self.assertEqual(cerebras["apiKey"], "$CEREBRAS_API_KEY")
        self.assertEqual(groq["baseUrl"], "https://api.groq.com/openai/v1")
        self.assertEqual(groq["apiKey"], "$GROQ_API_KEY")
        cerebras_ids = [m["id"] for m in cerebras["models"]]
        groq_ids = [m["id"] for m in groq["models"]]
        self.assertEqual(cerebras_ids, ["gpt-oss-120b", "qwen-3.8-27b", "inkling-2-small"])
        self.assertEqual(groq_ids, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"])
        by_id = {m["id"]: m for m in cerebras["models"]}
        self.assertEqual(by_id["gpt-oss-120b"]["thinkingLevels"], ["low", "medium", "high"])
        self.assertEqual(by_id["qwen-3.8-27b"]["thinkingLevels"], ["none", "low", "medium", "high"])
        self.assertEqual(
            by_id["inkling-2-small"]["thinkingLevels"],
            ["none", "minimal", "low", "medium", "high", "xhigh"],
        )
        groq_by_id = {m["id"]: m for m in groq["models"]}
        self.assertEqual(groq_by_id["openai/gpt-oss-120b"]["cost"]["input"], 0.33)
        self.assertEqual(groq_by_id["openai/gpt-oss-120b"]["cost"]["output"], 0.71)
        self.assertEqual(groq_by_id["openai/gpt-oss-20b"]["cost"]["input"], 0.17)
        self.assertEqual(groq_by_id["qwen/qwen3.8-27b"]["cost"]["output"], 4.00)
        # Cerebras prices were read from api.cerebras.ai during this change.
        self.assertEqual(by_id["gpt-oss-120b"]["cost"]["input"], 0.35)
        self.assertEqual(by_id["gpt-oss-120b"]["cost"]["output"], 0.75)

    def test_credential_slots_include_cerebras_and_groq(self):
        names = [slot["name"] for slot in KNOWN_CREDENTIAL_SLOTS]
        self.assertIn("CEREBRAS_API_KEY", names)
        self.assertIn("GROQ_API_KEY", names)

    def test_cerebras_call_params_use_flat_reasoning_effort(self):
        spec = {
            "reasoning": True,
            "thinking": "medium",
            "max_tokens": 1024,
            "compat": {
                "maxTokensField": "max_completion_tokens",
                "thinkingFormat": "reasoning-effort",
                "reasoningFormat": "parsed",
            },
        }
        params = default_call_params(spec)
        self.assertEqual(params["max_completion_tokens"], 1024)
        self.assertEqual(params["reasoning_effort"], "medium")
        self.assertEqual(params["reasoning_format"], "parsed")
        self.assertNotIn("reasoning", params)
        self.assertNotIn("max_tokens", params)


if __name__ == "__main__":
    unittest.main()
