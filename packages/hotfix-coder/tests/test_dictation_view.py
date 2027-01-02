"""Pure dictation view helpers: status, insert spacing, rows, and setup steps."""

import unittest

from hotfix_coder.dictation import catalog
from hotfix_coder.neo_v7 import dictation_view
from hotfix_coder.neo_v7.i18n import set_language


class DictationViewTests(unittest.TestCase):
    def setUp(self):
        self._previous = None
        set_language("en")

    def test_status_line_listening_and_transcribing(self):
        """Listening shows elapsed seconds and Release to finish. Transcribing is one word."""
        listening = dictation_view.status_line("listening", 1.2, 0.5, "full")
        self.assertIn("Listening", listening)
        self.assertIn("1.2s", listening)
        self.assertIn("Release to finish", listening)
        self.assertEqual(dictation_view.status_line("transcribing", 0, 0, "full"), "Transcribing...")

    def test_level_glyphs_grow_with_level(self):
        """A louder level fills more of the meter."""
        quiet = dictation_view.level_glyphs(0.0)
        loud = dictation_view.level_glyphs(1.0)
        self.assertEqual(len(quiet), 6)
        self.assertEqual(len(loud), 6)
        self.assertNotEqual(quiet, loud)

    def test_insert_with_spacing_adds_one_leading_space(self):
        """A non-empty draft that does not end in whitespace gets one leading space."""
        self.assertEqual(dictation_view.insert_with_spacing("", "hello"), "hello")
        self.assertEqual(dictation_view.insert_with_spacing("hello", "world"), " world")
        self.assertEqual(dictation_view.insert_with_spacing("hello ", "world"), "world")
        self.assertEqual(dictation_view.insert_with_spacing("hello", "  "), "")

    def test_failure_sentence_covers_every_kind(self):
        """Each failure kind has a non-empty sentence."""
        for kind in ("auth", "credits", "rate", "format", "network", "server", "empty"):
            sentence = dictation_view.failure_sentence(kind)
            self.assertTrue(sentence)

    def test_provider_and_model_rows(self):
        """Provider rows name key saved or no key. Model rows keep catalog order."""
        data = catalog.load_catalog()
        rows = dictation_view.provider_rows(data, lambda name: name == "OPENROUTER_API_KEY")
        self.assertEqual(rows[0]["id"], "openrouter")
        self.assertIn("key saved", rows[0]["label"])
        self.assertIn("no key", rows[1]["label"])
        models = dictation_view.model_rows(catalog.provider_entry("openrouter"))
        self.assertEqual(models[0]["id"], "elevenlabs/scribe-v3")
        self.assertEqual(len(models), 5)

    def test_setup_steps_skip_key_and_single_model(self):
        """A saved key skips the key step. Deepgram skips the model step."""
        openrouter = catalog.provider_entry("openrouter")
        deepgram = catalog.provider_entry("deepgram")
        self.assertEqual(
            dictation_view.setup_steps(openrouter, False),
            ["provider", "key", "model", "check", "try"],
        )
        self.assertEqual(
            dictation_view.setup_steps(openrouter, True),
            ["provider", "model", "check", "try"],
        )
        self.assertEqual(
            dictation_view.setup_steps(deepgram, True),
            ["provider", "check", "try"],
        )

    def test_settings_rows_name_hold_key_and_missing_mic(self):
        """Settings rows include the hold key and Not found when the mic is missing."""
        rows = dictation_view.settings_rows(
            {"provider": "openrouter", "model": "elevenlabs/scribe-v3"},
            {"ok": False, "name": ""},
            False,
        )
        labels = [row[0] for row in rows]
        self.assertEqual(labels, ["Provider", "Model", "Key", "Hold key", "Microphone"])
        self.assertEqual(rows[2][1], "Missing")
        self.assertEqual(rows[4][1], "Not found")
