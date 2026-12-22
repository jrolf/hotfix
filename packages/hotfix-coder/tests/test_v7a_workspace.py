"""V7a S4 IDE guards: `/cd` and `/pwd` reach the engine from the composer, and the bar follows.

In both V7a sessions the only way to change workspace was to quit and relaunch inside the
repo, which is where "relaunch inside the repository" came from. These tests drive the real
full-screen app: typed slash commands go through the same ``on_composer_submitted`` path a
person uses, the engine swaps the session through ``build_session``, and the top bar reads
the new folder because it asks ``engine.session.cwd`` on every redraw.

The model is a scripted fake with no network, like the other pilots in this suite.
"""

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest

_HARNESS_TESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
if _HARNESS_TESTS not in sys.path:
    sys.path.insert(0, _HARNESS_TESTS)

from conversation_fixtures import (  # noqa: E402
    CONVERSATION_SCRIPT,
    ScriptedConversationLLM,
    _make_repo,
    _make_session,
)

from hotfix_harness.conversation import SessionEngine  # noqa: E402

try:
    from hotfix_coder.interface import Composer, InterfaceApp
except ImportError:  # pragma: no cover - the tui extras are optional
    InterfaceApp = None

SIZE = (130, 46)


def _git_repo(path):
    """Create a second throwaway repository so ``/cd`` has a real target to switch to."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as handle:
        handle.write("# other\n")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


@unittest.skipIf(InterfaceApp is None, "textual is not installed")
class WorkspaceCommandTests(unittest.TestCase):
    """`/cd` and `/pwd` behave the same from the composer as they do in the engine."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._other = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ["TFC_HOME"] = self._home.name
        _make_repo(self._repo.name)
        _git_repo(self._other.name)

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
        self._other.cleanup()

    def _engine(self):
        """Build the engine over the first repository, with persistence under the test home."""
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        sessions_dir = os.path.join(self._home.name, "sessions")
        return SessionEngine(_make_session(self._repo.name, llm), sessions_dir=sessions_dir)

    def _run(self, scenario):
        """Drive the app headlessly and hand ``scenario`` the app, pilot, engine, and notices.

        ``notices`` collects the text of every quiet system note the app mounts, which is
        where slash-command output lands. Reading the mounted widget's text is Textual
        version sensitive, so the collector wraps the app's own notice call instead.
        """
        engine = self._engine()

        async def main():
            app = InterfaceApp(engine)
            notices = []
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                original_notice = app._notice

                def _record(text):
                    notices.append(str(text))
                    original_notice(text)

                app._notice = _record
                await scenario(app, pilot, engine, notices)

        asyncio.run(main())

    def test_bare_cd_reports_the_current_workspace(self):
        async def scenario(app, pilot, engine, notices):
            composer = app.query_one("#composer", Composer)
            composer.text = "/cd"
            composer.post_message(Composer.Submitted("/cd"))
            await pilot.pause(0.2)

            self.assertTrue(notices, "no notice was shown for /cd")
            self.assertIn(os.path.realpath(self._repo.name), notices[-1])
            self.assertEqual(os.path.realpath(engine.session.cwd), os.path.realpath(self._repo.name))

        self._run(scenario)

    def test_cd_into_another_repo_switches_the_engine_and_the_top_bar(self):
        async def scenario(app, pilot, engine, notices):
            before = engine.session.session_id
            composer = app.query_one("#composer", Composer)
            composer.text = "/cd %s" % self._other.name
            composer.post_message(Composer.Submitted("/cd %s" % self._other.name))
            await pilot.pause(0.3)

            self.assertEqual(engine.session.cwd, os.path.realpath(self._other.name))
            self.assertEqual(engine.session.session_id, before)
            self.assertIn("conversation carried over", notices[-1])
            brand = str(app.query_one("#brand").content)
            self.assertIn(os.path.basename(self._other.name), brand)
            self.assertNotIn(os.path.basename(self._repo.name), brand)

        self._run(scenario)

    def test_pwd_agrees_with_the_switched_workspace(self):
        async def scenario(app, pilot, engine, notices):
            composer = app.query_one("#composer", Composer)
            composer.text = "/cd %s" % self._other.name
            composer.post_message(Composer.Submitted("/cd %s" % self._other.name))
            await pilot.pause(0.3)

            composer.text = "/pwd"
            composer.post_message(Composer.Submitted("/pwd"))
            await pilot.pause(0.2)

            self.assertIn(os.path.realpath(self._other.name), notices[-1])

        self._run(scenario)


if __name__ == "__main__":
    unittest.main()
