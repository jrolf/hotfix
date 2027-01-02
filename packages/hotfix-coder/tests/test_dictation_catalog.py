"""The dictation catalog lists three providers, ranked models, and config checks."""

import unittest

from hotfix_coder.dictation import catalog


class DictationCatalogTests(unittest.TestCase):
    def test_three_providers_in_order(self):
        """OpenRouter is first, then ElevenLabs, then Deepgram."""
        data = catalog.load_catalog()
        ids = [row["id"] for row in data["providers"]]
        self.assertEqual(ids, ["openrouter", "elevenlabs", "deepgram"])

    def test_openrouter_lists_five_ranked_models(self):
        """The OpenRouter shortlist is five models, best first, Scribe v3 default."""
        provider = catalog.provider_entry("openrouter")
        ids = [row["id"] for row in provider["models"]]
        self.assertEqual(len(ids), 5)
        self.assertEqual(ids[0], "elevenlabs/scribe-v3")
        self.assertEqual(catalog.default_model("openrouter"), "elevenlabs/scribe-v3")
        self.assertEqual(ids[-1], "assemblyai/universal-3-6-pro")

    def test_model_ids_are_unique_and_complete(self):
        """Every model row has id, name, why, upload, and keyterms. Ids do not repeat."""
        seen = set()
        for provider in catalog.load_catalog()["providers"]:
            for row in provider["models"]:
                for field in ("id", "name", "why", "upload", "keyterms"):
                    self.assertIn(field, row, (provider["id"], row))
                self.assertIn(row["upload"], ("flac", "wav"))
                self.assertIsInstance(row["keyterms"], bool)
                key = (provider["id"], row["id"])
                self.assertNotIn(key, seen)
                seen.add(key)
        self.assertGreaterEqual(len(seen), 8)

    def test_dictation_config_defaults_are_off(self):
        """Empty settings leave dictation off with empty provider and model."""
        config = catalog.dictation_config({})
        self.assertEqual(
            config,
            {"enabled": False, "provider": "", "model": "", "language": ""},
        )
        filled = catalog.dictation_config(
            {"dictation_enabled": True, "dictation_provider": "openrouter"}
        )
        self.assertTrue(filled["enabled"])
        self.assertEqual(filled["model"], "elevenlabs/scribe-v3")

    def test_config_problem_names_the_gap(self):
        """Each missing piece returns one sentence. A complete config returns empty."""
        off = catalog.dictation_config({})
        self.assertEqual(catalog.config_problem(off, lambda name: "key"), "Dictation is off.")

        no_provider = catalog.dictation_config({"dictation_enabled": True})
        self.assertEqual(
            catalog.config_problem(no_provider, lambda name: "key"),
            "Choose a dictation provider.",
        )

        ready = catalog.dictation_config(
            {
                "dictation_enabled": True,
                "dictation_provider": "openrouter",
                "dictation_model": "elevenlabs/scribe-v3",
            }
        )
        self.assertEqual(
            catalog.config_problem(ready, lambda name: ""),
            "Save an OpenRouter key to use dictation.",
        )
        self.assertEqual(catalog.config_problem(ready, lambda name: "sk-test"), "")

        unknown = dict(ready)
        unknown["provider"] = "nope"
        self.assertEqual(
            catalog.config_problem(unknown, lambda name: "sk-test"),
            "That dictation provider is not listed.",
        )
