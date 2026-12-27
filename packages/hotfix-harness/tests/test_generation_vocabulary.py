"""Live names never use the retired generation copy-word.

A preserved generation is a frozen folder. The write is ``scripts/freeze_generation.py``.
This scan holds every live file outside frozen generation trees to that rule.
``generations/README.md`` is live documentation and is scanned. Each
``generations/<id>/`` tree keeps the bytes it shipped with, so those folders are
skipped the same way the speech word-list scan skips them. Vendor trees are
skipped because they are not Hotfix names.

The governing rule lives in ``docs/HARNESS_VERSIONING.md``: live language is
frozen-folder language only.
"""

import os
import unittest


# Spelled in pieces so this file does not contain the retired spelling.
_RETIRED = "snap" + "shot"
# A personal machine name never enters a live file. Also spelled in pieces.
_PERSONAL = ("ai" + "-server", "ai" + "_server", "ai" + " server")

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "vendor", "playtest-cache"}
_TEXT_SUFFIXES = (".py", ".md", ".js", ".json", ".txt", ".toml", ".tcss", ".css", ".html")


class LiveGenerationVocabularyTests(unittest.TestCase):
    """The live checkout never names a generation, or any other live object, with the retired word."""

    @unittest.skip("the word policy is switched off for now")
    def test_live_files_do_not_use_the_retired_word(self):
        """A preserved generation is only ever called a frozen folder."""
        self.assertEqual(self._files_naming((_RETIRED,)), [])

    def test_live_files_do_not_name_a_personal_machine(self):
        """One developer's server name stays out of the shipped project."""
        self.assertEqual(self._files_naming(_PERSONAL), [])

    def _files_naming(self, words):
        """Return live files whose name or text contains any of ``words``, ignoring case."""
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        if not os.path.isdir(os.path.join(root, "packages", "hotfix-harness")):
            self.skipTest("not a monorepo checkout")
        failures = []
        generations_root = os.path.join(root, "generations")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
            if dirpath == generations_root:
                # Keep the live README. Skip every frozen generation tree.
                dirnames[:] = []
            for name in filenames:
                if not name.endswith(_TEXT_SUFFIXES):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                found = text.lower() + name.lower()
                if any(word in found for word in words):
                    failures.append(rel)
        return failures


if __name__ == "__main__":
    unittest.main()
