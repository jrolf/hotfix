"""Release version steps, exact pins, and the Python the installers ask for."""

import os
import sys
import unittest
from unittest import mock


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SCRIPTS = os.path.join(ROOT, "scripts")
RELEASE = os.path.join(SCRIPTS, "release.py")


@unittest.skipUnless(os.path.isfile(RELEASE), "scripts/release.py is not in this tree")
class ReleasePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SCRIPTS not in sys.path:
            sys.path.insert(0, SCRIPTS)
        src = os.path.join(ROOT, "packages", "hotfix-coder", "src")
        if src not in sys.path:
            sys.path.insert(0, src)

    def test_next_version_takes_the_smallest_step_and_rolls_at_nine(self):
        """The last number rises by one and never passes 9."""
        import release

        self.assertEqual(release.next_version("0.18.1"), "0.18.2")
        self.assertEqual(release.next_version("0.18.9"), "0.19.0")
        self.assertEqual(release.next_version("0.9.9"), "0.10.0")
        self.assertEqual(release.next_version("1.2.3"), "1.2.4")

    def test_declared_pins_are_exact(self):
        """Every live requirement is an exact pin, and the four packages agree."""
        import dependency_env

        declared = dependency_env.declared_pins(ROOT)
        self.assertEqual(declared["problems"], [])
        self.assertEqual(declared["runtime"]["textual"], "8.2.8")
        self.assertEqual(declared["runtime"]["thoughtflow"], "0.3.3")

    def test_installers_ask_for_the_tested_python_and_install_no_library_apart(self):
        """The install scripts, the uv command, and the Homebrew formula stay on Python 3.12."""
        from hotfix_coder.libraries import TESTED_PYTHON

        install_sh = _read(os.path.join(ROOT, "installers", "install.sh"))
        install_ps1 = _read(os.path.join(ROOT, "installers", "install.ps1"))
        version_json = _read(os.path.join(ROOT, "installers", "version.json"))
        formula = _read(os.path.join(SCRIPTS, "update_homebrew_formula.py"))
        self.assertIn('PYTHON_VERSION="%s"' % TESTED_PYTHON, install_sh)
        self.assertIn("$PythonVersion = \"%s\"" % TESTED_PYTHON, install_ps1)
        self.assertIn("uv tool install --python %s hotfix-coder" % TESTED_PYTHON, version_json)
        self.assertIn('python@%s' % TESTED_PYTHON, formula)
        self.assertNotIn("uv pip install", install_sh)
        self.assertNotIn("uv pip install", install_ps1)
        self.assertNotIn('"pip", "install"', formula)

    def test_a_failed_pypi_check_keeps_the_tags_and_holds_homebrew(self):
        """A failed install check still tags and releases, and does not write the formula."""
        import release

        calls = []

        def fake_publish(out_dir, token, testpypi=False):
            calls.append("publish")
            return ["hotfix_coder-0.18.2-py3-none-any.whl"]

        def fake_tag(root, version, out_dir, create_gh_release=False):
            calls.append("github" if create_gh_release else "tag")
            return "v" + version

        def fake_generation_tags(root, version, bundles):
            calls.append("generation-tags")
            return ["gen/neo-04b/v" + version]

        def fake_push(root, tags):
            calls.append(("push", tuple(tags)))

        def fake_verify(root, version):
            calls.append("verify")
            raise RuntimeError("PyPI did not match the pins.")

        def fake_formula(tap_dir, version):
            calls.append("formula")
            return "Formula/hotfix.rb"

        with mock.patch.object(release, "_resolve_publish_token", return_value="pypi-test"):
            with mock.patch.object(release, "_publish_distributions", side_effect=fake_publish):
                with mock.patch.object(release, "_create_git_tag_and_github_release", side_effect=fake_tag):
                    with mock.patch.object(release, "_tag_generation_commits", side_effect=fake_generation_tags):
                        with mock.patch.object(release, "_push_release_tags", side_effect=fake_push):
                            with mock.patch.object(release, "verify_published", side_effect=fake_verify):
                                with mock.patch("update_homebrew_formula.write_formula", side_effect=fake_formula):
                                    finished = release.finish_publish(
                                        ROOT,
                                        "0.18.2",
                                        ROOT,
                                        [{"id": "neo-04b"}],
                                        publish=True,
                                        tag=True,
                                        github_release=True,
                                        tap_dir="/tmp/hotfix-tap",
                                    )
        self.assertEqual(finished["exit"], 1)
        self.assertFalse(finished["ok"])
        self.assertIn("publish", calls)
        self.assertIn("github", calls)
        self.assertIn(("push", ("v0.18.2", "gen/neo-04b/v0.18.2")), calls)
        self.assertIn("verify", calls)
        self.assertNotIn("formula", calls)
        self.assertIn("update_homebrew_formula.py", finished["formula_command"])
        # gh refuses a tag that is not on GitHub yet, so the push must come first.
        pushed = calls.index(("push", ("v0.18.2", "gen/neo-04b/v0.18.2")))
        self.assertLess(calls.index("tag"), pushed)
        self.assertLess(pushed, calls.index("github"))
        self.assertLess(calls.index("github"), calls.index("verify"))


def _read(path):
    """Return the text of ``path``."""
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
