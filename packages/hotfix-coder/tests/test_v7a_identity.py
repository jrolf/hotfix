"""V7a IDE identity surfaces: the banner, the top-bar badge, ``/self``, and the picker.

Each of these is a place the person asks "which Hotfix is this?", and in the
sessions V7a responds to they disagreed with each other: the top bar showed a
coder package number, the agent quoted a hardcoded slug, and the picker showed
raw version strings with no active marker. These tests pin them to the single
harness identity module.

The pilots run a scripted model with no network, like the other pilots in this
suite.
"""

import asyncio
import contextlib
import io
import os
import sys
import tempfile
import unittest

from hotfix_coder import __version__ as coder_version
from unittest import mock

from hotfix_coder import cli
from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__ as harness_version

_HARNESS_TESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
if _HARNESS_TESTS not in sys.path:
    sys.path.insert(0, _HARNESS_TESTS)

from conversation_fixtures import (  # noqa: E402
    CONVERSATION_SCRIPT,
    ScriptedConversationLLM,
    _make_repo,
    _make_session,
)
from hotfix_harness.config import list_tfc_harnesses  # noqa: E402
from hotfix_harness.conversation import SessionEngine  # noqa: E402

try:
    from textual.widgets import OptionList

    from hotfix_coder.interface import HarnessPickerModal, InterfaceApp, _resolve_version_tag
except ImportError:  # pragma: no cover - the tui extras are optional
    InterfaceApp = None

SIZE = (130, 46)


def _engine_in(workdir, home):
    """Build a conversational engine over a throwaway repo and home.

    ``TFC_HOME`` is set by the caller, so this helper stays a pure factory and
    the caller owns restoring the environment.
    """
    _make_repo(workdir)
    llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
    session = _make_session(workdir, llm)
    return SessionEngine(session, sessions_dir=os.path.join(home, "sessions"))


class VersionBannerTests(unittest.TestCase):
    def test_version_line_leads_with_the_generation_badge(self):
        line = cli._version_line()
        self.assertTrue(line.startswith("Hotfix %s" % HARNESS_GENERATION), line)
        self.assertIn("hotfix-harness %s" % harness_version, line)
        self.assertIn("hotfix-coder %s" % coder_version, line)

    def test_version_flag_prints_the_banner(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            # The launch is resolved but never started, so nothing is unpacked here.
            choice = {"build": {"id": "hotfix-neo-03a"}, "id": "neo-03a", "error": ""}
            with mock.patch.object(cli, "_launch_choice", return_value=(choice, None)):
                self.assertEqual(cli.main(["--version"]), 0)
        printed = buffer.getvalue()
        self.assertTrue(printed.startswith("Hotfix NEO-03A "), printed)
        self.assertIn(harness_version, printed)

    def test_top_bar_badge_is_the_generation(self):
        self.assertEqual(_resolve_version_tag(), HARNESS_GENERATION)


class SelfCommandTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ["TFC_HOME"] = self._home.name

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self._home.cleanup()
        self._repo.cleanup()

    def test_self_report_names_badge_versions_and_sources(self):
        if InterfaceApp is None:
            self.skipTest("textual is not installed")

        async def scenario():
            app = InterfaceApp(_engine_in(self._repo.name, self._home.name))
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                return app._self_report()

        report = asyncio.run(scenario())
        self.assertIn("%s (%s)" % (HARNESS_GENERATION, HARNESS_ID), report)
        self.assertIn("hotfix-coder %s" % coder_version, report)
        self.assertIn("Engine ", report)
        self.assertIn("Interface ", report)


class HarnessPickerTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ["TFC_HOME"] = self._home.name

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self._home.cleanup()
        self._repo.cleanup()

    def test_picker_labels_the_built_in_build_with_its_badge(self):
        if InterfaceApp is None:
            self.skipTest("textual is not installed")

        builds = list_tfc_harnesses()
        if not builds:
            self.skipTest("no harness builds are discoverable here")

        async def scenario():
            app = InterfaceApp(_engine_in(self._repo.name, self._home.name))
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                app.push_screen(HarnessPickerModal(builds))
                await pilot.pause()
                option_list = app.screen.query_one("#harness-list", OptionList)
                labels = []
                for index in range(option_list.option_count):
                    labels.append(str(option_list.get_option_at_index(index).prompt))
                return labels

        labels = asyncio.run(scenario())
        joined = " ".join(labels)
        self.assertIn("NEO-03A", joined)
        self.assertNotIn(HARNESS_GENERATION, joined)


if __name__ == "__main__":
    unittest.main()
