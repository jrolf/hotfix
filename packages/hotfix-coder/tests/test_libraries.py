"""The tested library pins, and the drift report a playtest and doctor both read."""

import unittest
from unittest import mock

from hotfix_coder import libraries


class ParsePinTests(unittest.TestCase):
    def test_parse_pin_reads_exact_versions_and_rejects_open_requirements(self):
        """An exact pin is kept. An extra or a marker does not change the version. An open range is refused."""
        self.assertEqual(libraries.parse_pin("textual==8.2.8"), ("textual", "8.2.8"))
        self.assertEqual(libraries.parse_pin("hotfix-harness[embed]==0.18.2"), ("hotfix-harness", "0.18.2"))
        self.assertEqual(
            libraries.parse_pin('numpy==2.5.5; extra == "embed"'),
            ("numpy", "2.5.5"),
        )
        self.assertIsNone(libraries.parse_pin("textual>=8.2.8"))
        self.assertIsNone(libraries.parse_pin("rich>=13.7"))


class TestedLibraryTests(unittest.TestCase):
    def test_checkout_pins_name_the_sixteen_tested_libraries(self):
        """A source checkout reads the same sixteen pins the release installs."""
        pins = libraries.tested_libraries()
        self.assertEqual(
            sorted(pins),
            [
                "cffi",
                "linkify-it-py",
                "markdown-it-py",
                "mdit-py-plugins",
                "mdurl",
                "numpy",
                "platformdirs",
                "pycparser",
                "pygments",
                "rich",
                "sounddevice",
                "soundfile",
                "textual",
                "thoughtflow",
                "typing-extensions",
                "tzdata",
            ],
        )
        self.assertEqual(pins["textual"], "8.2.8")
        self.assertEqual(pins["thoughtflow"], "0.3.3")

    def test_library_drift_reports_a_changed_library_and_a_different_python(self):
        """A moved library and a different Python are both named. A matching set is quiet."""
        pins = {"textual": "8.2.8", "rich": "15.0.0"}

        def fake_version(name):
            if name == "textual":
                return "6.11.0"
            if name == "rich":
                return "15.0.0"
            raise AssertionError(name)

        fake_python = mock.Mock(major=3, minor=13)
        with mock.patch.object(libraries, "tested_libraries", return_value=pins):
            with mock.patch("importlib.metadata.version", side_effect=fake_version):
                with mock.patch.object(libraries.sys, "version_info", fake_python):
                    drift = libraries.library_drift()
        names = [row["name"] for row in drift]
        self.assertIn("python", names)
        self.assertIn("textual", names)
        self.assertNotIn("rich", names)
        textual = [row for row in drift if row["name"] == "textual"][0]
        self.assertEqual(textual["installed"], "6.11.0")
        self.assertEqual(textual["tested"], "8.2.8")
