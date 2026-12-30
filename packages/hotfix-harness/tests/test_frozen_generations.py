"""Frozen generation folders (``generations/<id>``) stay what their GENERATION.json says.

Two kinds of check. The unit tests build a tiny fake generation in a temp directory and
exercise ``read_generation_folder`` and ``forge_from_generation_folder``. The inventory
test walks the real ``generations/`` folder of a monorepo checkout and holds every
committed folder to its recorded hash, identity, and the no-private-paths rule; it skips
itself anywhere there is no such folder (a forged build, an installed package).
"""

import json
import os
import tempfile
import unittest

from hotfix_harness.ext.version_forge import (
    GENERATION_FILE_NAME,
    compute_source_tree_hash,
    forge_from_generation_folder,
    read_generation_folder,
)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
PRIVATE_PATH = "/Users/" + "jar"

# The members the installed Neo V7 interface cannot do without when it hosts a
# generation in a child process (``hotfix_coder/engine_host.py``). It guards the
# rest with ``hasattr``, so older trees may lack them.
HOSTED_CORE = (
    "add_listener",
    "remove_listener",
    "submit",
    "abort",
    "answer",
    "is_running",
    "state",
    "visible_messages",
    "handle_slash",
    "set_mode",
    "set_model",
    "list_models",
    "list_sessions",
    "load_session",
    "new_session",
    "save",
)


def _write_fake_generation(root, gen="hfx-v7z"):
    """Write a minimal valid frozen folder under ``root`` and return its path."""
    folder = os.path.join(root, gen)
    pkg = os.path.join(folder, "packages", "hotfix-harness", "src", "hotfix_harness")
    os.makedirs(pkg)
    with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as handle:
        handle.write('__version__ = "9.9.9"\nHARNESS_GENERATION = "HFX-V7Z"\nHARNESS_ID = "%s"\n' % gen)
    doc = {
        "id": gen,
        "label": "HFX-V7Z",
        "version": "9.9.9",
        "harness_id": gen,
        "source": {"kind": "git", "ref": "v7z", "commit": "a" * 40, "dirty": False, "note": ""},
        "source_hash": compute_source_tree_hash(pkg),
        "signature_events": [],
        "eval_settings": {},
    }
    with open(os.path.join(folder, GENERATION_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(doc, handle)
    return folder


class GenerationFolderUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_clean_folder_reads_back_its_document(self):
        folder = _write_fake_generation(self.root)
        doc = read_generation_folder(folder)
        self.assertEqual(doc["id"], "hfx-v7z")

    def test_an_edited_tree_is_refused(self):
        folder = _write_fake_generation(self.root)
        init = os.path.join(folder, "packages", "hotfix-harness", "src", "hotfix_harness", "__init__.py")
        with open(init, "a", encoding="utf-8") as handle:
            handle.write("# edited after the freeze\n")
        with self.assertRaises(ValueError) as ctx:
            read_generation_folder(folder)
        self.assertIn("edited", str(ctx.exception))

    def test_a_tree_that_declares_another_identity_is_refused(self):
        folder = _write_fake_generation(self.root)
        doc_path = os.path.join(folder, GENERATION_FILE_NAME)
        with open(doc_path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
        doc["harness_id"] = "hfx-v7a"
        with open(doc_path, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        with self.assertRaises(ValueError):
            read_generation_folder(folder)

    def test_forging_from_a_folder_reproduces_the_recorded_hash(self):
        folder = _write_fake_generation(self.root)
        home = os.path.join(self.root, "home")
        result = forge_from_generation_folder(folder, home_dir=home)
        self.assertTrue(result["ok"], result)
        manifest = result["manifest"]
        self.assertEqual(manifest["id"], "hotfix-v7z")
        self.assertEqual(manifest["source_hash"], read_generation_folder(folder)["source_hash"])
        self.assertEqual(manifest["generation"], "HFX-V7Z")  # read from the tree, not from the forging process

    def test_forging_refuses_an_edited_folder(self):
        folder = _write_fake_generation(self.root)
        init = os.path.join(folder, "packages", "hotfix-harness", "src", "hotfix_harness", "__init__.py")
        with open(init, "a", encoding="utf-8") as handle:
            handle.write("# drift\n")
        with self.assertRaises(ValueError):
            forge_from_generation_folder(folder, home_dir=os.path.join(self.root, "home"))


class CommittedGenerationInventoryTests(unittest.TestCase):
    """Every folder under the repo's ``generations/`` is intact and free of private paths."""

    def _folders(self):
        base = os.path.join(REPO_ROOT, "generations")
        if not os.path.isdir(base):
            self.skipTest("no generations/ folder beside packages/")
        found = []
        for name in sorted(os.listdir(base)):
            folder = os.path.join(base, name)
            if os.path.isfile(os.path.join(folder, GENERATION_FILE_NAME)):
                found.append(folder)
        return found

    def test_every_hotfix_generation_matches_its_document(self):
        for folder in self._folders():
            with open(os.path.join(folder, GENERATION_FILE_NAME), "r", encoding="utf-8") as handle:
                doc = json.load(handle)
            if not str(doc.get("id", "")).startswith("hfx-"):
                continue
            with self.subTest(generation=doc["id"]):
                read_generation_folder(folder)

    def test_every_tfc_generation_matches_its_hash(self):
        for folder in self._folders():
            with open(os.path.join(folder, GENERATION_FILE_NAME), "r", encoding="utf-8") as handle:
                doc = json.load(handle)
            if not str(doc.get("id", "")).startswith("tfc-"):
                continue
            with self.subTest(generation=doc["id"]):
                self.assertEqual(compute_source_tree_hash(os.path.join(folder, "tfc")), doc["source_hash"])

    def test_every_registered_generation_can_be_hosted(self):
        """Being registered means the current interface can run it.

        A source scan, not an import: two ``hotfix_harness`` trees cannot share a
        process. ``scripts/check_hosted_generations.py`` opens them for real.
        """
        registry_path = os.path.join(
            REPO_ROOT, "packages", "hotfix-harness", "src", "hotfix_harness", "data", "generations.json",
        )
        if not os.path.isfile(registry_path):
            self.skipTest("no generations.json beside packages/")
        with open(registry_path, "r", encoding="utf-8") as handle:
            registry = json.load(handle)

        folders = {os.path.basename(folder) for folder in self._folders()}
        for entry in registry.get("generations") or []:
            gen_id = entry.get("id")
            if gen_id not in folders:
                continue
            package = os.path.join(
                REPO_ROOT, "generations", gen_id, "packages", "hotfix-harness", "src", "hotfix_harness",
            )
            with self.subTest(generation=gen_id):
                with open(os.path.join(package, "conversation", "engine.py"), "r", encoding="utf-8") as handle:
                    engine_source = handle.read()
                missing = [name for name in HOSTED_CORE if "def %s(" % name not in engine_source]
                self.assertEqual([], missing)
                with open(os.path.join(package, "session_factory.py"), "r", encoding="utf-8") as handle:
                    self.assertIn("def build_session(", handle.read())

    def test_every_shipped_non_installed_generation_has_a_frozen_folder(self):
        """A registry row that a release packs must resolve to generations/<id>/.

        The installed ``HARNESS_ID`` is the wheel itself and needs no frozen
        folder. Every other registered id ships as a bundle, including V7A
        while V7C is the installed harness.
        """
        registry_path = os.path.join(
            REPO_ROOT,
            "packages",
            "hotfix-harness",
            "src",
            "hotfix_harness",
            "data",
            "generations.json",
        )
        init_path = os.path.join(
            REPO_ROOT,
            "packages",
            "hotfix-harness",
            "src",
            "hotfix_harness",
            "__init__.py",
        )
        if not os.path.isfile(registry_path) or not os.path.isfile(init_path):
            self.skipTest("no generations.json beside packages/")
        with open(registry_path, "r", encoding="utf-8") as handle:
            registry = json.load(handle)
        installed_id = ""
        with open(init_path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("HARNESS_ID"):
                    installed_id = line.split("=", 1)[1].strip().strip("\"'")
                    break
        self.assertTrue(installed_id, "HARNESS_ID is missing from the live harness")
        for entry in registry.get("generations") or []:
            gen_id = entry.get("id")
            if not gen_id or gen_id == installed_id:
                continue
            folder = os.path.join(REPO_ROOT, "generations", gen_id)
            with self.subTest(generation=gen_id):
                if not os.path.isdir(folder):
                    from hotfix_harness.ext.version_forge import variant_parent_id

                    parent_id = variant_parent_id(gen_id, os.path.join(REPO_ROOT, "generations"))
                    if parent_id:
                        folder = os.path.join(REPO_ROOT, "generations", parent_id)
                self.assertTrue(os.path.isdir(folder), folder)
                read_generation_folder(folder)

    def test_no_generation_carries_a_private_path(self):
        for folder in self._folders():
            for dirpath, _dirs, files in os.walk(folder):
                for name in files:
                    try:
                        with open(os.path.join(dirpath, name), "r", encoding="utf-8") as handle:
                            text = handle.read()
                    except (UnicodeDecodeError, OSError):
                        continue
                    self.assertNotIn(PRIVATE_PATH, text, os.path.join(dirpath, name))


if __name__ == "__main__":
    unittest.main()
