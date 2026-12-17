"""Side-by-side harness generations: forge from a git ref, identity guard, launch resolution.

A generation that is not the built-in harness runs from its own folder under
``<HOTFIX_HOME>/versions/hotfix-<gen>``. These tests pin the four rules that
keep that separation intact:

- ``hfx-<gen>`` names resolve to the forged folder, and the built-in
  generation resolves to the built-in install.
- ``forge_generation`` builds the folder from one git commit, coder included,
  and refuses a tree whose ``HARNESS_ID`` does not match the requested name.
- Only a verified build is ever a launch target, and a stale pin falls back
  to the built-in harness instead of failing.
- A process running from a forged folder never redirects into another build.
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness import HARNESS_ID
from hotfix_harness.config import normalize_harness_id
from hotfix_harness.ext.version_forge import (
    forge_generation,
    list_forged_versions,
    resolve_launch_build,
)
from hotfix_harness.tools.common import harness_package_root


def _write(path, text):
    """Write ``text`` to ``path``, creating parent folders."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _git(repo, *args):
    """Run a git command in ``repo`` and return stdout; raise on failure."""
    proc = subprocess.run(["git"] + list(args), cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _make_generation_repo(root, harness_id, generation):
    """Create a minimal monorepo with one harness generation committed on branch ``v7z``.

    Only the files the forge reads are present: the harness ``__init__.py``
    that declares identity, and a coder marker that proves the coder came from
    this tree rather than from the running install.
    """
    init_text = (
        '__version__ = "0.0.1"\n'
        'HARNESS_GENERATION = "%s"\n'
        'HARNESS_ID = "%s"\n' % (generation, harness_id)
    )
    _write(os.path.join(root, "packages", "hotfix-harness", "src", "hotfix_harness", "__init__.py"), init_text)
    _write(os.path.join(root, "packages", "hotfix-coder", "src", "hotfix_coder", "__init__.py"), 'MARK = "tree"\n')
    _git(root, "init", "-q", "-b", "v7z")
    _git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "gen")
    return _git(root, "rev-parse", "HEAD")


def _mark_verified(home, build_id):
    """Flip ``verified`` in a forged manifest, standing in for a passing ``test_harness_version``."""
    path = os.path.join(home, "versions", build_id, "manifest.json")
    with open(path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    manifest["verified"] = True
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle)


class GenerationIdTests(unittest.TestCase):
    """Generation names map to folders; the built-in generation maps to the built-in install."""

    def test_other_generations_resolve_to_their_folder(self):
        self.assertEqual(normalize_harness_id("HFX-V7B"), "hotfix-v7b")
        self.assertEqual(normalize_harness_id("hfx-v7c"), "hotfix-v7c")

    def test_builtin_generation_and_aliases_resolve_to_builtin(self):
        for name in (HARNESS_ID, HARNESS_ID.upper(), "hotfix", "default"):
            self.assertEqual(normalize_harness_id(name), "hotfix", name)

    def test_legacy_tfc_names_are_unchanged(self):
        self.assertEqual(normalize_harness_id("v4c"), "tfc-v4c")


class ForgeGenerationTests(unittest.TestCase):
    """``forge_generation`` freezes a whole tree from one commit, guarded by declared identity."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self._tmp.name, "repo")
        self.home = os.path.join(self._tmp.name, "home")
        os.makedirs(self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def test_forge_builds_folder_from_the_ref(self):
        commit = _make_generation_repo(self.repo, "hfx-v7z", "HFX-V7Z")

        result = forge_generation("hfx-v7z", "v7z", repo_dir=self.repo, home_dir=self.home)

        self.assertTrue(result["ok"], result)
        manifest = result["manifest"]
        self.assertEqual(manifest["id"], "hotfix-v7z")
        self.assertEqual(manifest["generation"], "HFX-V7Z")
        self.assertEqual(manifest["git_commit"], commit)
        self.assertFalse(manifest["verified"])
        coder_init = os.path.join(manifest["pythonpath"], "hotfix_coder", "__init__.py")
        with open(coder_init, "r", encoding="utf-8") as handle:
            self.assertIn('MARK = "tree"', handle.read())
        rows = list_forged_versions(home_dir=self.home)
        self.assertEqual([(row["id"], row["generation"]) for row in rows], [("hotfix-v7z", "HFX-V7Z")])

    def test_forge_refuses_a_tree_that_claims_another_generation(self):
        _make_generation_repo(self.repo, "hfx-v7a", "HFX-V7A")

        result = forge_generation("hfx-v7z", "v7z", repo_dir=self.repo, home_dir=self.home)

        self.assertFalse(result["ok"])
        self.assertIn("HARNESS_ID", result["error"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "versions", "hotfix-v7z")))

    def test_forge_reports_an_unknown_ref(self):
        _make_generation_repo(self.repo, "hfx-v7z", "HFX-V7Z")

        result = forge_generation("hfx-v7z", "no-such-branch", repo_dir=self.repo, home_dir=self.home)

        self.assertFalse(result["ok"])
        self.assertIn("no-such-branch", result["error"])


class ResolveLaunchBuildTests(unittest.TestCase):
    """Only verified forged builds are launch targets, and forged processes never redirect."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self._tmp.name, "home")
        repo = os.path.join(self._tmp.name, "repo")
        os.makedirs(repo)
        _make_generation_repo(repo, "hfx-v7z", "HFX-V7Z")
        result = forge_generation("hfx-v7z", "v7z", repo_dir=repo, home_dir=self.home)
        self.assertTrue(result["ok"], result)
        self.forged_pkg = os.path.join(result["manifest"]["pythonpath"], "hotfix_harness")
        self.builtin_root = harness_package_root()

    def tearDown(self):
        self._tmp.cleanup()

    def _pin(self, value):
        """Write ``default_harness`` into this test's settings file."""
        with open(os.path.join(self.home, "settings.json"), "w", encoding="utf-8") as handle:
            json.dump({"default_harness": value}, handle)

    def test_unverified_build_is_refused_with_a_reason(self):
        choice = resolve_launch_build("hfx-v7z", home_dir=self.home, running_root=self.builtin_root)
        self.assertIsNone(choice["build"])
        self.assertIn("has not passed", choice["error"])

    def test_verified_build_is_the_target_by_flag_or_pin(self):
        _mark_verified(self.home, "hotfix-v7z")

        by_flag = resolve_launch_build("hfx-v7z", home_dir=self.home, running_root=self.builtin_root)
        self._pin("hotfix-v7z")
        by_pin = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(by_flag["build"]["id"], "hotfix-v7z")
        self.assertEqual(by_pin["build"]["id"], "hotfix-v7z")

    def test_builtin_request_overrides_the_pin(self):
        _mark_verified(self.home, "hotfix-v7z")
        self._pin("hotfix-v7z")

        choice = resolve_launch_build(HARNESS_ID, home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(choice, {"build": None, "id": "hotfix", "error": ""})

    def test_missing_pinned_build_reports_instead_of_running(self):
        self._pin("hotfix-gone")
        choice = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)
        self.assertIsNone(choice["build"])
        self.assertIn("not installed", choice["error"])

    def test_forged_process_never_redirects(self):
        _mark_verified(self.home, "hotfix-v7z")
        self._pin("hotfix-v7z")

        choice = resolve_launch_build("", home_dir=self.home, running_root=self.forged_pkg)

        self.assertEqual(choice, {"build": None, "id": "", "error": ""})

    def test_explicit_flag_inside_a_forged_folder_is_an_error(self):
        _mark_verified(self.home, "hotfix-v7z")

        choice = resolve_launch_build("hfx-v7z", home_dir=self.home, running_root=self.forged_pkg)

        self.assertIsNone(choice["build"])
        self.assertIn("built-in hotfix", choice["error"])


if __name__ == "__main__":
    unittest.main()
