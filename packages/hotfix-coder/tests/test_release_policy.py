"""Release version steps, exact pins, and the Python the installers ask for."""

import os
import sys
import unittest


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

        install_sh = _read(os.path.join(ROOT, "site", "install.sh"))
        install_ps1 = _read(os.path.join(ROOT, "site", "install.ps1"))
        version_json = _read(os.path.join(ROOT, "site", "version.json"))
        formula = _read(os.path.join(SCRIPTS, "update_homebrew_formula.py"))
        self.assertIn('PYTHON_VERSION="%s"' % TESTED_PYTHON, install_sh)
        self.assertIn("$PythonVersion = \"%s\"" % TESTED_PYTHON, install_ps1)
        self.assertIn("uv tool install --python %s hotfix-coder" % TESTED_PYTHON, version_json)
        self.assertIn('python@%s' % TESTED_PYTHON, formula)
        self.assertNotIn("uv pip install", install_sh)
        self.assertNotIn("uv pip install", install_ps1)
        self.assertNotIn('"pip", "install"', formula)


def _read(path):
    """Return the text of ``path``."""
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
