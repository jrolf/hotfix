"""Speech blacklist: a banned spelling is out, including when more letters are attached.

``honestly`` is not a separate entry the scanner has to be taught. It is out because
the string ``honest`` is inside it. The same rule covers ``honesty`` and
``dishonestly``. A word that does not contain the spelling, such as
``comprehension``, is not the string ``comprehend`` and stays.

Fenced and inline code are copied through. Eval text is not passed through this
module at all; these tests cover the scanner the interactive voice calls.
"""

import os
import re
import unittest

from hotfix_harness import speech
from hotfix_harness.speech import LEMMAS, SpeechGate, contained_lemma, scrub


class SpeechBlacklistTests(unittest.TestCase):
    """The scanner itself, switched on for the length of each test."""

    def setUp(self):
        self.addCleanup(setattr, speech, "ACTIVE", speech.ACTIVE)
        speech.ACTIVE = True

    def test_switched_off_leaves_text_alone(self):
        speech.ACTIVE = False
        text = "Say it honestly, grapple with it, and feel free."
        self.assertEqual(scrub(text), text)

    def test_thirty_spellings_include_honest(self):
        self.assertEqual(len(LEMMAS), 30)
        self.assertEqual(len(set(LEMMAS)), 30)
        self.assertIn("honest", LEMMAS)
        self.assertIn("free", LEMMAS)

    def test_honestly_contains_honest_and_is_removed_from_speech(self):
        self.assertEqual(contained_lemma("honestly"), "honest")
        self.assertEqual(contained_lemma("Honesty"), "honest")
        self.assertEqual(contained_lemma("DISHONESTLY"), "honest")
        spoken = scrub("Say it honestly. In all honesty. That was dishonestly put.")
        self.assertNotIn("honest", spoken.lower())
        self.assertIn("directly", spoken)
        self.assertIn("directness", spoken)

    def test_unlisted_derivative_is_deleted(self):
        # Not in the replacement table. The spelling is still inside the token.
        spoken = scrub("An honestness remains.")
        self.assertNotIn("honest", spoken.lower())
        self.assertIn("remains", spoken)

    def test_changed_spelling_is_not_a_string_match(self):
        self.assertIsNone(contained_lemma("comprehension"))
        self.assertIn("comprehension", scrub("The comprehension holds."))

    def test_known_forms_keep_a_readable_sentence(self):
        self.assertEqual(scrub("Do not delve into it."), "Do not look into it.")
        self.assertEqual(scrub("A groundbreaking fix."), "A fix.")
        self.assertEqual(scrub("Grapple with the boundary."), "Work through the boundary.")
        self.assertEqual(scrub("We steal nothing."), "We take nothing.")

    def test_free_inside_a_longer_word_is_out(self):
        self.assertEqual(contained_lemma("freely"), "free")
        self.assertEqual(contained_lemma("freedom"), "free")
        self.assertEqual(contained_lemma("freeze"), "free")
        spoken = scrub("A free choice, spoken freely, is not freedom.")
        self.assertNotIn("free", spoken.lower())

    def test_code_fence_and_inline_code_keep_the_spelling(self):
        fenced = "Call `honestly()` then:\n\n```\nhonestly()\n```\n"
        self.assertEqual(scrub(fenced), fenced)
        self.assertIn("honestly", scrub("The function is `honestly` and that is code."))

    def test_split_derivative_is_one_token(self):
        gate = SpeechGate()
        first = gate.feed("Say it honest")
        second = gate.feed("ly now.")
        done = gate.finish()
        joined = first + second + done
        self.assertNotIn("honest", first.lower())
        self.assertNotIn("honest", joined.lower())
        self.assertEqual(joined, scrub("Say it honestly now."))

    def test_stream_matches_a_single_scrub(self):
        text = "Do not delve. Say it honestly.\n```\nhonestly()\n```\nThen stop."
        gate = SpeechGate()
        parts = []
        for i in range(0, len(text), 3):
            parts.append(gate.feed(text[i:i + 3]))
        parts.append(gate.finish())
        self.assertEqual("".join(parts), scrub(text))

    def test_case_is_carried(self):
        self.assertEqual(scrub("Honestly, no."), "Directly, no.")
        self.assertEqual(scrub("HONEST."), "DIRECT.")


@unittest.skipUnless(speech.ACTIVE, "the word policy is switched off")
class DocumentationBlacklistTests(unittest.TestCase):
    """Markdown in this repo is held to the same spellings."""

    def test_markdown_has_no_banned_token(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        # Three levels up is the repo root in a checkout. In a forged folder it is the
        # whole Hotfix home (plans, sessions, other builds), which is not this repo's
        # documentation, so the scan only runs where ``packages`` really is the parent.
        if not os.path.isdir(os.path.join(root, "packages", "hotfix-harness")):
            self.skipTest("not a monorepo checkout")
        failures = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in (".git", ".venv", "node_modules")]
            # The top-level ``generations`` folder holds frozen copies of older
            # trees, which keep the wording they shipped with.
            if dirpath == root:
                dirnames[:] = [name for name in dirnames if name != "generations"]
            for name in filenames:
                if not name.endswith(".md"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
                hits = []
                # The generation writer is named freeze_generation. The tokenizer
                # splits on underscore, so that identifier would otherwise look
                # like the banned spelling "free" inside "freeze".
                allowed_spans = [match.span() for match in re.finditer(r"freeze_generation", text, flags=re.I)]
                token_re = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")
                for match in token_re.finditer(text):
                    word = match.group(0)
                    lemma = contained_lemma(word)
                    if not lemma:
                        continue
                    start, end = match.span()
                    if word.lower() == "freeze" and any(span_start <= start and end <= span_end for span_start, span_end in allowed_spans):
                        continue
                    hits.append((word, lemma))
                if hits:
                    shown = ", ".join("%s (%s)" % pair for pair in hits[:8])
                    failures.append("%s: %s" % (os.path.relpath(path, root), shown))
        self.assertEqual(failures, [])
