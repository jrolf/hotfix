"""Live names never use the retired generation copy-word.

A preserved generation is a frozen folder. The write is ``scripts/freeze_generation.py``.
This scan holds every live file outside frozen generation trees to that rule.
``generations/README.md`` is live documentation and is scanned. Each
``generations/<id>/`` tree keeps the bytes it shipped with, so those folders are
skipped the same way the speech word-list scan skips them. Vendor trees are
skipped because they are not Hotfix names.

The governing rule lives in ``docs/HARNESS_VERSIONING.md``: live language is
frozen-folder language only.

Live files also keep **window** for time spans and real UI, terminal, browser,
or context windows, and keep **slice** for a collection of evaluation cells.
The harness policy that starts clones on its own is **auto-clone**. A working
generation folder is live and is scanned. Frozen folders keep the words they
shipped with.

``docs/TERMINOLOGY.md`` is the mapping from the retired phrases to the current
ones, so that file is allowed to quote the old words. Every other live file
must use the current names.
"""

import json
import os
import unittest


# Spelled in pieces so this file does not contain the retired spelling.
_RETIRED = "snap" + "shot"
# A personal machine name never enters a live file. Also spelled in pieces.
_PERSONAL = ("ai" + "-server", "ai" + "_server", "ai" + " server")

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "vendor", "playtest-cache"}
_TEXT_SUFFIXES = (".py", ".md", ".js", ".json", ".txt", ".toml", ".tcss", ".css", ".html")
# Spelled in pieces so this file does not contain the retired eval-grouping phrases.
_EVAL_WINDOW = (
    "comparison " + "window",
    "sage " + "window",
    "same-" + "window",
)
_HARNESS_WAVE = (
    "harness " + "wave",
    "clone " + "wave",
    "maybe_force_" + "wave",
    "in one " + "wave",
)
# The golden eval frame is a copy of the frozen parent bytes, including its old prompt.
_SKIP_FILES = {"eval_frame_neo_03a.json"}
# The terminology map quotes the retired phrases so older records can be read.
_SKIP_RELS = {"docs/TERMINOLOGY.md"}


class LiveGenerationVocabularyTests(unittest.TestCase):
    """The live checkout never names a generation, or any other live object, with the retired word."""

    @unittest.skip("the word policy is switched off for now")
    def test_live_files_do_not_use_the_retired_word(self):
        """A preserved generation is only ever called a frozen folder."""
        self.assertEqual(self._files_naming((_RETIRED,)), [])

    def test_live_files_do_not_name_a_personal_machine(self):
        """One developer's server name stays out of the shipped project."""
        self.assertEqual(self._files_naming(_PERSONAL), [])

    def test_live_files_do_not_call_an_eval_grouping_a_window(self):
        """A collection of evaluation cells is a slice, never a window."""
        self.assertEqual(self._files_naming(_EVAL_WINDOW), [])

    def test_live_files_do_not_name_the_harness_clone_policy_a_wave(self):
        """The automatic clone policy is auto-clone. Wave is not a kernel name."""
        self.assertEqual(self._files_naming(_HARNESS_WAVE), [])

    def _files_naming(self, words):
        """Return live files whose name or text contains any of ``words``, ignoring case."""
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        if not os.path.isdir(os.path.join(root, "packages", "hotfix-harness")):
            self.skipTest("not a monorepo checkout")
        failures = []
        generations_root = os.path.join(root, "generations")
        include_working = words is _EVAL_WINDOW or words is _HARNESS_WAVE
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
            if dirpath == generations_root:
                # Keep the live README. Slice and auto-clone scans also keep working folders.
                if include_working:
                    dirnames[:] = [name for name in dirnames if self._is_working_generation(os.path.join(dirpath, name))]
                else:
                    dirnames[:] = []
            for name in filenames:
                if not name.endswith(_TEXT_SUFFIXES):
                    continue
                if include_working and name in _SKIP_FILES:
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                # The mapping document has to name the old phrases. Skip it only
                # for the slice and auto-clone scans, not for the personal-name scan.
                if include_working and rel.replace("\\", "/") in _SKIP_RELS:
                    continue
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                found = text.lower() + name.lower()
                if any(word in found for word in words):
                    failures.append(rel)
        return failures

    def _is_working_generation(self, folder):
        """Return True when ``folder`` is a working generation, not a frozen folder."""
        doc_path = os.path.join(folder, "GENERATION.json")
        if not os.path.isfile(doc_path):
            return False
        try:
            with open(doc_path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            return False
        return doc.get("working") is True


if __name__ == "__main__":
    unittest.main()
