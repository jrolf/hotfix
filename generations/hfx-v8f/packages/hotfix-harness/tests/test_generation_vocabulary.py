"""Live names never use the retired generation copy-word.

A preserved generation is a frozen folder. The write is ``scripts/freeze_generation.py``.
This scan holds every live file outside ``generations/`` to that rule. Frozen folders
keep the bytes they shipped with, so the scan skips that directory the same way the
speech word-list scan does. Vendor trees are skipped because they are not Hotfix names.

The governing ban is stated in ``docs/HARNESS_VERSIONING.md`` and ``generations/README.md``.
Those two pages are the only live Markdown files allowed to name the retired word, and
only so a later agent can see the ban.
"""

import os
import unittest


# Spelled in pieces so this file does not trip its own scan.
_RETIRED = "snap" + "shot"

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "vendor"}
_TEXT_SUFFIXES = (".py", ".md", ".js", ".json", ".txt", ".toml")
_BAN_PAGES = {
    os.path.join("docs", "HARNESS_VERSIONING.md"),
    os.path.join("generations", "README.md"),
}


class LiveGenerationVocabularyTests(unittest.TestCase):
    """The live checkout never names a generation, or any other live object, with the retired word."""

    def test_live_files_do_not_use_the_retired_word(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        if not os.path.isdir(os.path.join(root, "packages", "hotfix-harness")):
            self.skipTest("not a monorepo checkout")
        failures = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
            if dirpath == root:
                dirnames[:] = [name for name in dirnames if name != "generations"]
            for name in filenames:
                if name == "test_generation_vocabulary.py":
                    continue
                if not name.endswith(_TEXT_SUFFIXES):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                if rel in _BAN_PAGES:
                    continue
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                if _RETIRED in text.lower() or _RETIRED in name.lower():
                    failures.append(rel)
        self.assertEqual(failures, [])
