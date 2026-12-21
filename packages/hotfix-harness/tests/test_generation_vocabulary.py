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

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "vendor", "playtest-cache"}
_TEXT_SUFFIXES = (".py", ".md", ".js", ".json", ".txt", ".toml")


class LiveGenerationVocabularyTests(unittest.TestCase):
    """The live checkout never names a generation, or any other live object, with the retired word."""

    def test_live_files_do_not_use_the_retired_word(self):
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
                if _RETIRED in text.lower() or _RETIRED in name.lower():
                    failures.append(rel)
        self.assertEqual(failures, [])
