"""Side-by-side harness generations: ids, the pin, folders, bundles, and launch resolution.

A generation that is not the default runs from its own folder under
``<HOTFIX_HOME>/versions/hotfix-<gen>``. These tests pin the rules that keep
that separation intact:

- Generation ids are absolute (``hfx-v7b`` means V7B whichever tree asks), and
  every "default" alias an older settings file may hold means the default.
- ``forge_generation`` builds the folder from one git commit, coder included,
  and refuses a tree whose ``HARNESS_ID`` does not match the requested name.
- A release bundle fills the folder on first use and again after an upgrade,
  and a folder forged from git is left alone.
- Only a verified build is ever a launch target, and a stale pin falls back
  to the default harness instead of failing.
- A process running from a forged folder never redirects into another build;
  its ``bin/hotfix-home`` is the way back to the installed Hotfix.
"""

import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

from hotfix_harness import HARNESS_ID, __version__, generations
from hotfix_harness.config import normalize_harness_id
from hotfix_harness.ext.version_forge import _write_launcher_script, forge_generation, list_forged_versions
from hotfix_harness.generations import (
    current_pin,
    default_generation_id,
    ensure_generation_folder,
    generation_folder_id,
    is_generation_id,
    list_generations,
    normalize_generation_id,
    resolve_launch_build,
    save_harness_pin,
)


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


def _plant_verified_folder(home, folder_id, generation, harness_id):
    """Plant a verified side-by-side folder without going through ``forge_generation``.

    ``forge_generation`` still requires an ``hfx-`` id, which is why a registered
    id such as ``neo-01a`` is planted here rather than forged from git.
    """
    folder = os.path.join(home, "versions", folder_id)
    src_pkg = os.path.join(folder, "src", "hotfix_harness")
    os.makedirs(src_pkg, exist_ok=True)
    init_text = (
        '__version__ = "0.1.0"\n'
        'HARNESS_GENERATION = "%s"\n'
        'HARNESS_ID = "%s"\n' % (generation, harness_id)
    )
    _write(os.path.join(src_pkg, "__init__.py"), init_text)
    launcher = os.path.join(folder, "bin", "hotfix")
    _write(launcher, "#!/bin/sh\n")
    os.chmod(launcher, 0o755)
    manifest = {
        "id": folder_id,
        "generation": generation,
        "pythonpath": os.path.join(folder, "src"),
        "bin": launcher,
        "verified": True,
        "release": __version__,
    }
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle)
    return folder


def _make_bundle(path, harness_id, generation, release):
    """Write a release bundle the way ``scripts/release.py`` lays one out.

    The tree holds only the identity file the materializer checks, plus the
    ``generation.json`` metadata that records which release built it.
    """
    init_text = (
        '__version__ = "%s"\n'
        'HARNESS_GENERATION = "%s"\n'
        'HARNESS_ID = "%s"\n' % (release, generation, harness_id)
    )
    members = {
        "packages/hotfix-harness/src/hotfix_harness/__init__.py": init_text,
        generations.BUNDLE_METADATA_NAME: json.dumps({"release": release, "git_commit": "abc123"}),
    }
    with tarfile.open(path, "w:gz") as tar:
        for name, text in members.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


class GenerationIdTests(unittest.TestCase):
    """Generation ids are absolute; every default alias means the default generation."""

    def test_generation_ids_are_absolute(self):
        self.assertEqual(normalize_harness_id("HFX-V7B"), "hfx-v7b")
        self.assertEqual(normalize_harness_id("neo-03a"), "neo-03a")
        self.assertEqual(normalize_harness_id(HARNESS_ID.upper()), HARNESS_ID)

    def test_a_registered_generation_folder_id_names_the_generation(self):
        # ``hotfix-neo-03a`` is the folder id of the default generation.
        self.assertEqual(normalize_harness_id("hotfix-neo-03a"), "neo-03a")

    def test_default_aliases_name_the_default_generation(self):
        for name in ("", "latest", "LATEST", "default", "hotfix", "hfx"):
            self.assertEqual(normalize_harness_id(name), default_generation_id(), name)

    def test_local_and_legacy_names_are_unchanged(self):
        self.assertEqual(normalize_harness_id("hotfix-0.6.1-exp"), "hotfix-0.6.1-exp")
        self.assertEqual(normalize_harness_id("v4c"), "tfc-v4c")

    def test_a_registered_non_hfx_id_is_a_generation(self):
        # NEO-01A is registered under its own id. Older pin code treated that
        # spelling as a legacy tfc- build, which is why this case exists.
        self.assertTrue(is_generation_id("NEO-01C"))
        self.assertEqual(normalize_generation_id("NEO-01C"), "neo-01c")
        self.assertEqual(normalize_harness_id("neo-01c"), "neo-01c")
        self.assertEqual(normalize_harness_id("hotfix-neo-01c"), "neo-01c")
        self.assertEqual(generation_folder_id("neo-01c"), "hotfix-neo-01c")
        # A retired id is still a generation id, so a pin can be recognized.
        self.assertTrue(is_generation_id("neo-01a"))
        self.assertEqual(normalize_harness_id("neo-01a"), "neo-01a")
        self.assertEqual(generation_folder_id("hfx-v7b"), "hotfix-v7b")
        self.assertFalse(is_generation_id("hotfix-0.6.1-exp"))


class PinTests(unittest.TestCase):
    """One writer stores the canonical id, and an empty settings file means the default."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_nothing_pinned_means_the_default_generation(self):
        self.assertEqual(current_pin(home_dir=self.home), default_generation_id())

    def test_save_writes_the_canonical_id_and_listings_mark_it(self):
        written = save_harness_pin("NEO-01C", home_dir=self.home)

        self.assertEqual(written, "neo-01c")
        with open(os.path.join(self.home, "settings.json"), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["default_harness"], "neo-01c")
        pinned = [row["id"] for row in list_generations(home_dir=self.home) if row["pinned"]]
        self.assertEqual(pinned, ["neo-01c"])

    def test_a_neo_pin_round_trips_as_the_generation_id(self):
        written = save_harness_pin("NEO-01F", home_dir=self.home)

        self.assertEqual(written, "neo-01f")
        self.assertEqual(current_pin(home_dir=self.home), "neo-01f")
        pinned = [row["id"] for row in list_generations(home_dir=self.home) if row["pinned"]]
        self.assertEqual(pinned, ["neo-01f"])

    def test_listing_leads_with_the_default_and_covers_the_registry(self):
        rows = list_generations(home_dir=self.home)
        self.assertEqual(rows[0]["id"], default_generation_id())
        self.assertEqual(default_generation_id(), "neo-06b")
        self.assertFalse(any(row["id"] == HARNESS_ID for row in rows))
        registered = [row["id"] for row in generations.load_registry()["generations"]]
        self.assertEqual(sorted(row["id"] for row in rows), sorted(registered))
        self.assertEqual(sorted(registered), ["neo-01c", "neo-01f", "neo-03a", "neo-03c", "neo-03d", "neo-04a", "neo-04b", "neo-05", "neo-05a", "neo-05b", "neo-05c", "neo-06", "neo-06a", "neo-06b", "neo-06c"])

    def test_every_later_generation_ships_the_skill_loader(self):
        """Every folder after the first five loads skills, including the roots a client names."""
        root = os.path.join(os.path.dirname(__file__), "..", "..", "..", "generations")
        if not os.path.isdir(root):
            self.skipTest("no generations folder beside this package")
        before_skills = {"neo-01c", "neo-01f", "neo-03a", "neo-03c", "neo-03d"}
        for gen in sorted(os.listdir(root)):
            if gen in before_skills or not os.path.isfile(os.path.join(root, gen, "GENERATION.json")):
                continue
            package = os.path.join(root, gen, "packages", "hotfix-harness", "src", "hotfix_harness")
            self.assertTrue(os.path.isfile(os.path.join(package, "prompt", "skills.py")), gen)
            with open(os.path.join(package, "session_factory.py"), encoding="utf-8") as handle:
                self.assertIn("skill_dirs", handle.read(), gen)


class BundleTests(unittest.TestCase):
    """A shipped bundle fills a generation folder on first use and after an upgrade."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self._tmp.name, "home")
        self.bundle = os.path.join(self._tmp.name, "hfx-v7b.tar.gz")

    def tearDown(self):
        self._tmp.cleanup()

    def _ensure(self):
        """Run ``ensure_generation_folder`` with this test's bundle as the shipped one."""
        with mock.patch.object(generations, "bundle_path", return_value=self.bundle):
            return ensure_generation_folder("hfx-v7b", home_dir=self.home)

    def _marker(self, result):
        """Return the path of a file planted in the folder to detect a later re-unpack."""
        return os.path.join(result["row"]["path"], "planted-marker")

    def test_first_use_unpacks_a_verified_folder(self):
        _make_bundle(self.bundle, "hfx-v7b", "HFX-V7B", __version__)

        result = self._ensure()

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["row"]["id"], "hotfix-v7b")
        self.assertTrue(result["row"]["verified"])
        self.assertEqual(result["row"]["release"], __version__)

    def test_a_current_folder_is_reused(self):
        _make_bundle(self.bundle, "hfx-v7b", "HFX-V7B", __version__)
        first = self._ensure()
        open(self._marker(first), "w").close()

        second = self._ensure()

        self.assertTrue(os.path.exists(self._marker(second)))

    def test_a_folder_from_an_earlier_release_is_replaced(self):
        _make_bundle(self.bundle, "hfx-v7b", "HFX-V7B", "0.0.1")
        first = self._ensure()
        open(self._marker(first), "w").close()

        second = self._ensure()

        self.assertTrue(second["ok"], second)
        self.assertFalse(os.path.exists(self._marker(second)))

    def test_a_bundle_that_claims_another_generation_is_refused(self):
        _make_bundle(self.bundle, "hfx-v7a", "HFX-V7A", __version__)

        result = self._ensure()

        self.assertFalse(result["ok"])
        self.assertIn("HARNESS_ID", result["error"])


class HomeLauncherTests(unittest.TestCase):
    """``bin/hotfix-home`` drops the folder from PYTHONPATH and runs the installed Hotfix."""

    def test_home_launcher_strips_only_the_folder_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_python = os.path.join(tmp, "python")
            with open(fake_python, "w", encoding="utf-8") as handle:
                handle.write('#!/bin/sh\necho "PYTHONPATH=${PYTHONPATH-unset} ARGS=$*"\n')
            os.chmod(fake_python, 0o755)
            folder_src = os.path.join(tmp, "build", "src")
            _write_launcher_script(os.path.join(tmp, "build", "bin", "hotfix"), fake_python, folder_src)
            home_bin = os.path.join(tmp, "build", "bin", "hotfix-home")

            alone = subprocess.run([home_bin, "--resume", "s1"], capture_output=True, text=True,
                                   env={"PYTHONPATH": folder_src, "PATH": os.environ.get("PATH", "")})
            mixed = subprocess.run([home_bin], capture_output=True, text=True,
                                   env={"PYTHONPATH": folder_src + ":/other", "PATH": os.environ.get("PATH", "")})

        self.assertEqual(alone.stdout.strip(), "PYTHONPATH=unset ARGS=-m hotfix_coder --resume s1")
        self.assertEqual(mixed.stdout.strip(), "PYTHONPATH=/other ARGS=-m hotfix_coder")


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
    """Only verified builds are launch targets, and forged processes never redirect.

    ``hfx-v7z`` is not in the registry, standing in for a new generation (V7D)
    that a developer forged from its branch before any release ships it.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self._tmp.name, "home")
        repo = os.path.join(self._tmp.name, "repo")
        os.makedirs(repo)
        _make_generation_repo(repo, "hfx-v7z", "HFX-V7Z")
        result = forge_generation("hfx-v7z", "v7z", repo_dir=repo, home_dir=self.home)
        self.assertTrue(result["ok"], result)
        self.forged_pkg = os.path.join(result["manifest"]["pythonpath"], "hotfix_harness")
        # A stand-in for the installed (not forged) package. The real package root
        # is the forged folder itself whenever these tests run from a forged build,
        # and a forged process never redirects, which would fail every case here.
        self.builtin_root = os.path.join(self._tmp.name, "installed", "hotfix_harness")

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

    def test_an_unreleased_generation_pin_launches_its_forged_folder(self):
        _mark_verified(self.home, "hotfix-v7z")
        self._pin("hfx-v7z")

        choice = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(choice["id"], "hfx-v7z")
        self.assertEqual(choice["build"]["id"], "hotfix-v7z")

    def test_default_request_overrides_the_pin(self):
        _mark_verified(self.home, "hotfix-v7z")
        self._pin("hotfix-v7z")

        choice = resolve_launch_build("default", home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(choice["id"], default_generation_id())
        self.assertEqual(choice["error"], "")
        self.assertIsNotNone(choice["build"])
        self.assertEqual(choice["build"]["id"], "hotfix-neo-06b")

    def test_the_unlisted_installed_host_is_not_a_launch_target(self):
        choice = resolve_launch_build(HARNESS_ID, home_dir=self.home, running_root=self.builtin_root)
        self.assertIsNone(choice["build"])
        self.assertIn("neo-03a", choice["error"])
        self.assertIn(HARNESS_ID, choice["error"])

    def test_missing_pinned_build_reports_instead_of_running(self):
        self._pin("hotfix-gone")
        choice = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)
        self.assertIsNone(choice["build"])
        self.assertIn("not installed", choice["error"])

    def test_forged_process_never_redirects(self):
        _mark_verified(self.home, "hotfix-v7z")
        self._pin("hotfix-v7z")

        choice = resolve_launch_build("", home_dir=self.home, running_root=self.forged_pkg)

        self.assertEqual(choice, {"build": None, "id": "", "error": "", "notice": ""})

    def test_explicit_flag_inside_a_forged_folder_is_an_error(self):
        _mark_verified(self.home, "hotfix-v7z")

        choice = resolve_launch_build("hfx-v7z", home_dir=self.home, running_root=self.forged_pkg)

        self.assertIsNone(choice["build"])
        self.assertIn("installed hotfix", choice["error"])

    def test_a_checkout_folder_makes_a_registered_generation_available(self):
        """A source checkout can offer a registered generation before any bundle is packed."""
        folder = generations.checkout_generation_folder("neo-03a")
        self.assertTrue(folder.endswith(os.path.join("generations", "neo-03a")))
        rows = {row["id"]: row for row in list_generations(home_dir=self.home)}
        self.assertTrue(rows["neo-03a"]["available"])
        self.assertIn(rows["neo-03a"]["source"], ("checkout", "folder", "bundled"))

    def test_a_verified_neo_folder_is_the_launch_target(self):
        _plant_verified_folder(self.home, "hotfix-neo-01c", "NEO-01C", "neo-01c")
        self._pin("neo-01c")

        by_flag = resolve_launch_build("neo-01c", home_dir=self.home, running_root=self.builtin_root)
        by_pin = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(by_flag["id"], "neo-01c")
        self.assertEqual(by_flag["build"]["id"], "hotfix-neo-01c")
        self.assertEqual(by_pin["build"]["id"], "hotfix-neo-01c")

    def test_a_retired_pin_falls_back_to_the_default(self):
        self._pin("neo-01a")

        choice = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)

        self.assertEqual(choice["id"], "neo-06b")
        self.assertIn("no longer shipped. Starting neo-06b", choice["notice"])
        self.assertEqual(choice["error"], "")

    def test_an_explicit_retired_harness_is_an_error(self):
        choice = resolve_launch_build("hfx-v7b", home_dir=self.home, running_root=self.builtin_root)

        self.assertIsNone(choice["build"])
        self.assertIn("hfx-v7b", choice["error"])
        self.assertIn("neo-03a", choice["error"])

    def test_a_release_leftover_for_a_retired_id_is_not_listed_or_launched(self):
        _plant_verified_folder(self.home, "hotfix-v7b", "HFX-V7B", "hfx-v7b")
        self._pin("hfx-v7b")

        rows = [row["id"] for row in list_generations(home_dir=self.home)]
        choice = resolve_launch_build("", home_dir=self.home, running_root=self.builtin_root)

        listing = generations.format_harness_listing(
            list_generations(home_dir=self.home), home_dir=self.home,
        )

        self.assertNotIn("hfx-v7b", rows)
        self.assertEqual(choice["id"], "neo-06b")
        self.assertNotIn("hfx", choice["notice"])
        self.assertNotIn("hfx", listing.lower())
        self.assertEqual(generations.effective_pin(home_dir=self.home), "neo-06b")

    def test_an_unpacked_folder_lists_what_this_release_ships(self):
        """The runnable copy drops its old registry; a second call writes nothing."""
        package = os.path.join(self._tmp.name, "copy", "hotfix_harness")
        os.makedirs(os.path.join(package, "data"))
        os.makedirs(os.path.join(package, "conversation"))
        registry = os.path.join(package, "data", "generations.json")
        engine = os.path.join(package, "conversation", "engine.py")
        with open(registry, "w", encoding="utf-8") as handle:
            json.dump({"default": "hfx-v7a", "generations": [{"id": "hfx-v7a"}]}, handle)
        with open(engine, "w", encoding="utf-8") as handle:
            handle.write('HELP = "(e.g. /harness v4c)"\n')
        config = os.path.join(package, "config.py")
        with open(config, "w", encoding="utf-8") as handle:
            handle.write(
                "def list_tfc_harnesses(projects_dir=None, active_root=None, home_dir=None):\n"
                "    return [{'id': 'neo-03a', 'generation': 'NEO-03A', 'status': 'default'},\n"
                "            {'id': 'hotfix-v7b', 'generation': 'HFX-V7B'},\n"
                "            {'id': 'hotfix-neo-01a', 'generation': 'NEO-01A'}, {'id': 'tfc-v4b'}]\n"
            )
        row = {"pythonpath": os.path.dirname(package)}

        generations._refresh_release_listing(row)
        first = [os.stat(path).st_mtime_ns for path in (registry, engine, config)]
        generations._refresh_release_listing(row)

        with open(registry, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), generations.load_registry())
        with open(engine, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), 'HELP = "(e.g. /harness neo-03c)"\n')
        namespace = {}
        with open(config, "r", encoding="utf-8") as handle:
            exec(handle.read(), namespace)
        self.assertEqual([item["id"] for item in namespace["list_tfc_harnesses"]()], ["neo-03a"])
        self.assertEqual(first, [os.stat(path).st_mtime_ns for path in (registry, engine, config)])


if __name__ == "__main__":
    unittest.main()
